"""
D1-A deliverable: spatially variable Manning's n.

WHY THIS FILE EXISTS (sih2.docx fix #2):
physics_engine.py's run_inertial_step currently takes a single scalar
n_manning=0.035 for the ENTIRE grid. That's the exact bug that made the
Machhu-II/Morbi validation run arrive ~42 min (calculated) vs. 20-30 min
(actual) -- a real channel drains much faster than n=0.035 assumes, and
a dense urban block is much slower.

This module fetches ESA WorldCover (free, 10m, no API key) land-cover
data, maps each class to a Manning's n value per config/lulc_to_n.json,
and resamples the result onto the SAME grid (shape + transform + crs) as
the DEM produced by fetch_dem.py -- so n_grid[r, c] and elevation_grid[r, c]
always refer to the same physical cell.

This file does NOT change physics_engine.py or main.py. It only produces
outputs/n_grid_{dam_id}_v1.npy for D1-B to wire in -- see HANDOFF.md.

Mirrors the local-first / live-fallback / cache-by-bbox-hash pattern
already used in fetch_dem.py and fetch_osm.py, so it behaves the same
way operationally (works offline once cached, doesn't silently return
fake data without saying so).
"""
import hashlib
import json
import os

import numpy as np
import rasterio
from rasterio.merge import merge
from rasterio.warp import reproject, Resampling

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_BASE_DIR, "cache")
_CONFIG_PATH = os.path.join(_BASE_DIR, "config", "lulc_to_n.json")
os.makedirs(_CACHE_DIR, exist_ok=True)

WORLDCOVER_BUCKET = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"


def _load_n_mapping():
    with open(_CONFIG_PATH, "r") as f:
        cfg = json.load(f)
    lookup = {int(code): entry["n"] for code, entry in cfg["classes"].items()}
    return lookup, cfg["default_n"]


def _worldcover_tile_name(lat_deg: float, lon_deg: float) -> str:
    """
    ESA WorldCover v200 tiles are 3x3 degree COGs named by the FLOORED
    (to a multiple of 3) lat/lon of their lower-left corner, e.g. a point
    at lat=18.45, lon=73.54 falls in tile N18E072.
    Verified against the official access pattern documented at
    https://github.com/ESA-WorldCover/esa-worldcover-datasets
    """
    lat_floor = int(np.floor(lat_deg / 3.0) * 3.0)
    lon_floor = int(np.floor(lon_deg / 3.0) * 3.0)
    ns = "N" if lat_floor >= 0 else "S"
    ew = "E" if lon_floor >= 0 else "W"
    return f"ESA_WorldCover_10m_2021_v200_{ns}{abs(lat_floor):02d}{ew}{abs(lon_floor):03d}_Map"


def _cache_key(south, west, north, east) -> str:
    s = f"lulc_{south:.4f}_{west:.4f}_{north:.4f}_{east:.4f}"
    return hashlib.md5(s.encode()).hexdigest()


def fetch_lulc_dataset(dam_id: str = "khadakwasla"):
    """
    Local-first read, mirroring fetch_dem_dataset()'s pattern exactly.
    Expects datasets/{dam_id}/lulc.tif -- NOT present yet for any dam;
    run prefetch_lulc_backup.py (mirrors prefetch_real_backup.py) once
    you're happy with a live fetch, to freeze it as offline fallback.
    """
    lulc_path = os.path.join(_BASE_DIR, "datasets", dam_id, "lulc.tif")
    if os.path.exists(lulc_path):
        print(f"[LULC] Loading real/local land-cover for dam: {dam_id}", flush=True)
        with rasterio.open(lulc_path) as src:
            return src.read(1), str(src.crs), src.transform
    print(f"[LULC Warning] No local dataset found at '{lulc_path}'. Caller should use fetch_lulc_live() or accept default_n everywhere.", flush=True)
    return None, None, None


def fetch_lulc_live(bbox: list, timeout: int = 40):
    """
    bbox = [south, west, north, east] -- SAME convention fetch_dem_live()
    already returns, so callers can pass it straight through.

    Order of attempts: disk cache -> ESA WorldCover S3 (direct /vsicurl/
    read + merge, same technique _fetch_copernicus_glo30 in fetch_dem.py
    uses). Raises on total failure -- caller decides fallback, we never
    silently return blank/fake land cover.
    """
    south, west, north, east = bbox
    cache_path = os.path.join(_CACHE_DIR, f"{_cache_key(south, west, north, east)}.tif")

    if os.path.exists(cache_path):
        print("[LULC-Live] Cache hit", flush=True)
        with rasterio.open(cache_path) as src:
            return src.read(1), str(src.crs), src.transform

    datasets = []
    seen_tiles = set()
    # WorldCover tiles are 3-degree, so step by 3 across the bbox.
    lat_t = int(np.floor(south / 3.0) * 3.0)
    while lat_t <= north:
        lon_t = int(np.floor(west / 3.0) * 3.0)
        while lon_t <= east:
            name = _worldcover_tile_name(lat_t + 0.1, lon_t + 0.1)
            if name not in seen_tiles:
                seen_tiles.add(name)
                url = f"/vsicurl/{WORLDCOVER_BUCKET}/{name}.tif"
                print(f"[LULC-Live]   fetching WorldCover tile {name}", flush=True)
                try:
                    datasets.append(rasterio.open(url))
                except Exception as e:
                    raise RuntimeError(
                        f"Could not open WorldCover tile {name} ({url}): {e}. "
                        f"If this bbox is genuinely outside 60N/60S land cover "
                        f"coverage or the bucket path changed, fall back to "
                        f"fetch_lulc_dataset() or default_n."
                    )
            lon_t += 3
        lat_t += 3

    mosaic, out_transform = merge(datasets, bounds=(west, south, east, north))
    crs = datasets[0].crs
    for d in datasets:
        d.close()

    with rasterio.open(
        cache_path, "w", driver="GTiff", height=mosaic.shape[1], width=mosaic.shape[2],
        count=1, dtype=mosaic.dtype, crs=crs, transform=out_transform,
    ) as dst:
        dst.write(mosaic[0], 1)
    print("[LULC-Live] WorldCover fetch succeeded, cached.", flush=True)
    return mosaic[0], str(crs), out_transform


def build_n_grid(lulc_grid, lulc_crs, lulc_transform, dem_shape, dem_crs, dem_transform):
    """
    THE integration point D1-B needs: reprojects/resamples the LULC class
    grid onto the DEM's exact shape+transform+crs (nearest-neighbor --
    class codes are categorical, averaging them would invent nonsense
    intermediate classes), then maps class codes -> n via
    config/lulc_to_n.json.

    Returns a float64 array of shape == dem_shape, safe to pass straight
    into physics_engine.py in place of the current scalar n_manning.
    """
    resampled_classes = np.zeros(dem_shape, dtype=np.float64)
    reproject(
        source=lulc_grid,
        destination=resampled_classes,
        src_transform=lulc_transform,
        src_crs=lulc_crs,
        dst_transform=dem_transform,
        dst_crs=dem_crs,
        resampling=Resampling.nearest,
    )

    n_lookup, default_n = _load_n_mapping()
    n_grid = np.full(dem_shape, default_n, dtype=np.float64)
    for class_code, n_value in n_lookup.items():
        n_grid[resampled_classes == class_code] = n_value

    return n_grid


def apply_channel_and_urban_overrides(n_grid, river_mask=None, building_mask=None):
    """
    sih2.docx fix #2, second half: "active river channels get LOWER
    roughness, dense urban gets HIGHER roughness" -- applied on top of
    the LULC lookup using the masks rasterize_masks.py produces, since a
    10m LULC pixel can misclassify a narrow channel or a single building.
    Call this AFTER build_n_grid(). Both masks are boolean arrays of the
    same shape as n_grid; either can be None if not available yet.
    """
    _, _ = _load_n_mapping()  # cheap re-read; keeps this function standalone-safe
    with open(_CONFIG_PATH, "r") as f:
        cfg = json.load(f)
    if river_mask is not None:
        n_grid = np.where(river_mask, cfg["river_channel_override_n"], n_grid)
    if building_mask is not None:
        n_grid = np.where(building_mask, cfg["dense_urban_override_n"], n_grid)
    return n_grid


def save_n_grid(n_grid, dam_id: str) -> str:
    """
    Additive helper (worklist/manifest consistency fix): build_n_grid()
    above only ever returned an in-memory array -- nothing wrote
    outputs/n_grid_{dam_id}_v1.npy to disk, even though that's the exact
    filename build_manifest.py's readiness check looks for. This is the
    missing save step; call it once you're happy with a given n_grid
    (after apply_channel_and_urban_overrides(), if you're using masks).
    """
    out_path = os.path.join(_BASE_DIR, "outputs", f"n_grid_{dam_id}_v1.npy")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    np.save(out_path, n_grid)
    print(f"[LULC] Saved {out_path}", flush=True)
    return out_path


if __name__ == "__main__":
    # Self-test: fetch a live LULC tile for Khadakwasla's bbox and confirm
    # the mapping produces a sane n_grid, resampled onto the REAL DEM's
    # shape/crs/transform (not a fake placeholder) -- otherwise the
    # n_grid.npy this writes to disk won't line up with elevation_grid at
    # all, which is exactly the mismatch build_manifest.py's acceptance
    # check ("n_grid.shape == elevation_grid.shape") exists to catch.
    from dam_config import DAMS
    from fetch_dem import fetch_dem_dataset

    dam_id = "khadakwasla"
    bbox = DAMS[dam_id]["bbox"]  # [south, west, north, east] per dam_config.py convention... see note below

    print(f"Self-test: fetching LULC for {dam_id} bbox={bbox}")
    lulc_grid, lulc_crs, lulc_transform = fetch_lulc_live(bbox=bbox)
    print(f"LULC grid shape: {lulc_grid.shape}, unique classes present: {sorted(set(np.unique(lulc_grid).tolist()))}")

    elevation_grid, _, dem_crs, dem_transform = fetch_dem_dataset(dam_id=dam_id)
    n_grid = build_n_grid(
        lulc_grid, lulc_crs, lulc_transform,
        dem_shape=elevation_grid.shape, dem_crs=dem_crs, dem_transform=dem_transform,
    )
    print(f"n_grid: shape={n_grid.shape}, min={n_grid.min():.3f}, max={n_grid.max():.3f}, mean={n_grid.mean():.3f}")
    assert not np.isnan(n_grid).any(), "n_grid contains NaNs!"
    assert n_grid.min() >= 0.02 and n_grid.max() <= 0.12, "n_grid outside expected range!"
    assert n_grid.shape == elevation_grid.shape, (
        f"MISMATCH -- n_grid shape {n_grid.shape} != DEM shape {elevation_grid.shape}. "
        f"This will break D1-B's integration."
    )
    save_n_grid(n_grid, dam_id=dam_id)
    print("Self-test passed.")