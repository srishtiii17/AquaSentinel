import hashlib
import math
import os
import numpy as np
import rasterio
import requests
from rasterio.merge import merge
from rasterio.transform import Affine, from_bounds, rowcol
from scipy.ndimage import distance_transform_edt

# Resolve paths relative to THIS file, not to whatever directory the
# process happened to be launched from. Using a plain relative string like
# "datasets/..." silently breaks (falls back to fake data with no error)
# the moment main.py is run from a different working directory -- e.g. via
# an IDE "Run" button, a different terminal, or a teammate's machine.
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_BASE_DIR, "cache")
os.makedirs(_CACHE_DIR, exist_ok=True)

# Free API key from https://portal.opentopography.org/myopentopo -- put it
# in an environment variable, never hardcode it in the source file.
OPENTOPO_API_KEY = os.environ.get("OPENTOPO_API_KEY", "")

# Real DEM elevations on Earth never go below this (Dead Sea shore is
# ~-430m) -- providers commonly stuff a large negative sentinel like
# -9999 or -32768 into "no data" pixels instead of (or in addition to)
# setting a proper nodata tag, so this catches those even when src.nodata
# is missing/wrong.
_VOID_SENTINEL_FLOOR = -9000.0


def fill_dem_voids(elevation: np.ndarray, nodata_value=None) -> np.ndarray:
    """
    D1-A deliverable: DEM void-filling (worklist item).

    WHY THIS EXISTS: SRTM/Copernicus/OpenTopography DEMs have real gaps --
    over water, steep radar shadow, or cloud-obscured tiles -- that come
    through as NaN or a sentinel value, not a real elevation. Before this
    fix, a void cell would flow straight into physics_engine.py's
    H = E + h and corrupt every downstream depth/velocity calculation for
    the rest of the grid (a single NaN in E poisons every H it touches,
    and from there every dh_dx/dh_dy computed against a neighbor).

    Fix: nearest-valid-neighbor fill via a Euclidean distance transform --
    each void cell takes the elevation of the closest real DEM cell. This
    is the standard, cheap DEM void-fill technique (as opposed to full
    interpolation/kriging, which is overkill for a rapid-response tool and
    not worth the extra dependency/runtime for a one-off preprocessing
    step).

    A void cell is one that is NaN, matches the source raster's own
    `nodata` tag (if provided), OR falls below a generic sentinel floor
    (see _VOID_SENTINEL_FLOOR) as a safety net for rasters that stuff a
    sentinel into the data without tagging it as nodata.
    """
    elevation = elevation.astype(np.float64)
    void_mask = np.isnan(elevation) | (elevation <= _VOID_SENTINEL_FLOOR)
    if nodata_value is not None and not (isinstance(nodata_value, float) and np.isnan(nodata_value)):
        void_mask |= np.isclose(elevation, nodata_value)

    n_voids = int(void_mask.sum())
    if n_voids == 0:
        return elevation
    if void_mask.all():
        raise ValueError(
            "fill_dem_voids: every cell in this DEM grid is void -- nothing "
            "valid to fill from. This bbox likely has no real coverage from "
            "this provider; try a different source or check the bbox."
        )

    print(
        f"[DEM] Void-filling {n_voids} cell(s) "
        f"({100.0 * n_voids / elevation.size:.2f}% of grid) via nearest-neighbor",
        flush=True,
    )
    _, indices = distance_transform_edt(
        void_mask, return_distances=True, return_indices=True
    )
    return elevation[tuple(indices)]


def transform_to_dx_meters(transform, center_lat):
    """Approximate real meters-per-pixel from an EPSG:4326 affine transform,
    using the dam's latitude to convert degrees -> meters (longitude degrees
    shrink toward the poles, latitude degrees don't)."""
    deg_per_pixel_x = abs(transform.a)
    deg_per_pixel_y = abs(transform.e)
    meters_per_deg_lat = 111320.0
    meters_per_deg_lon = 111320.0 * math.cos(math.radians(center_lat))
    dx_m = deg_per_pixel_x * meters_per_deg_lon
    dy_m = deg_per_pixel_y * meters_per_deg_lat
    return (dx_m + dy_m) / 2.0


def fetch_dem_dataset(dam_id: str = "khadakwasla"):

    dem_path = os.path.join(_BASE_DIR, "datasets", dam_id, "dem.tif")

    if os.path.exists(dem_path):
        print(f"[DEM] Loading real/local satellite DEM for dam: {dam_id}", flush=True)
        with rasterio.open(dem_path) as src:
            elevation_grid = src.read(1).astype(np.float64)
            elevation_grid = fill_dem_voids(elevation_grid, nodata_value=src.nodata)  # <-- return path 1/4
            bounds = [
                src.bounds.bottom,
                src.bounds.left,
                src.bounds.top,
                src.bounds.right,
            ]
            return elevation_grid, bounds, str(src.crs), src.transform

    print(
        f"[DEM Warning] No local dataset found at '{dem_path}'. Using fallback.",
        flush=True,
    )
    rows, cols = 200, 200
    x, y = np.linspace(0, 10, cols), np.linspace(0, 10, rows)
    X, Y = np.meshgrid(x, y)
    elevation_grid = 100.0 - (X * 2.0 + Y * 1.5) + np.sin(X) * 2.0
    # This synthetic grid is a closed-form formula -- it can never contain
    # a real "void" the way a satellite raster can. fill_dem_voids() is
    # still safe to call (no-op, returns unchanged) but is skipped here on
    # purpose: it would just be dead weight on every fallback call.
    bbox = [22.6, 70.7, 22.9, 71.0]
    south, west, north, east = bbox
    fallback_transform = from_bounds(west, south, east, north, cols, rows)
    return elevation_grid, bbox, "EPSG:4326", fallback_transform


def _bbox_from_latlon(lat: float, lon: float, volume_m3: float):
    """
    Part 1.1 of the spec: "compute a bounding box (radius scaled to
    volume/breach width -- bigger reservoir -> wider search area, roughly
    5-25 km)".

    We map volume onto that 5-25km range on a log scale, since reservoir
    volumes vary over many orders of magnitude (a small check dam vs. a
    Bhakra-sized reservoir) -- a linear scale would make almost every real
    dam land at the same radius.
    """
    radius_km = float(np.clip(5 + 4 * np.log10(max(volume_m3, 1e5) / 1e5), 5, 25))
    dlat = radius_km / 111.0  # 1 degree latitude is ~111km, everywhere
    dlon = radius_km / (111.0 * np.cos(np.radians(lat)) + 1e-6)  # longitude degrees shrink near the poles
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon, radius_km  # south, west, north, east


def _cache_key(south, west, north, east) -> str:
    s = f"{south:.4f}_{west:.4f}_{north:.4f}_{east:.4f}"
    return hashlib.md5(s.encode()).hexdigest()


def _copernicus_tile_name(lat_deg: float, lon_deg: float) -> str:
    """Copernicus GLO-30 tiles are named by the integer degree of their
    south-west corner, e.g. lat=22.7,lon=70.8 -> tile N22_00_E070_00."""
    lat_floor, lon_floor = int(np.floor(lat_deg)), int(np.floor(lon_deg))
    ns = "N" if lat_floor >= 0 else "S"
    ew = "E" if lon_floor >= 0 else "W"
    return f"Copernicus_DSM_COG_10_{ns}{abs(lat_floor):02d}_00_{ew}{abs(lon_floor):03d}_00_DEM"


def _fetch_copernicus_glo30(south, west, north, east):
    """
    Fallback DEM source: Copernicus GLO-30, hosted free (no API key) as
    Cloud-Optimized GeoTIFFs on AWS's Registry of Open Data. We read tiles
    directly over HTTPS (rasterio's /vsicurl/ lets it treat a URL like a
    file, only pulling the bytes it needs) and merge+crop to our bbox.
    """
    datasets = []
    for lat_t in range(int(np.floor(south)), int(np.floor(north)) + 1):
        for lon_t in range(int(np.floor(west)), int(np.floor(east)) + 1):
            name = _copernicus_tile_name(lat_t, lon_t)
            url = f"/vsicurl/https://copernicus-dem-30m.s3.amazonaws.com/{name}/{name}.tif"
            print(f"[DEM-Live]   fetching Copernicus tile {name}", flush=True)
            datasets.append(rasterio.open(url))
    mosaic, out_transform = merge(datasets, bounds=(west, south, east, north))
    crs = datasets[0].crs
    nodata = datasets[0].nodata
    for d in datasets:
        d.close()
    return mosaic[0], out_transform, crs, nodata


def fetch_dem_live(lat: float, lon: float, volume_m3: float = 1e8, timeout: int = 25):
    """
    Full auto-fetch pipeline matching Part 1.1 of the spec:
    fetch_dem(lat, lon, ...) -> (elevation_array, transform, crs)

    Order of attempts: disk cache -> OpenTopography -> Copernicus GLO-30.
    If ALL of those fail (no internet, provider down, no API key), we raise
    and let the caller (main.py) decide to fall back to the offline demo
    path -- we never silently return garbage data from here.
    """
    south, west, north, east, radius_km = _bbox_from_latlon(lat, lon, volume_m3)
    cache_path = os.path.join(_CACHE_DIR, f"dem_{_cache_key(south, west, north, east)}.tif")

    if os.path.exists(cache_path):
        print(f"[DEM-Live] Cache hit for bbox (~{radius_km:.0f}km radius around {lat:.4f},{lon:.4f})", flush=True)
        with rasterio.open(cache_path) as src:
            elevation = fill_dem_voids(src.read(1).astype(np.float64), nodata_value=src.nodata)  # <-- return path 2/4
            return elevation, [south, west, north, east], str(src.crs), src.transform

    if OPENTOPO_API_KEY:
        try:
            print(f"[DEM-Live] Requesting OpenTopography SRTMGL3 (~{radius_km:.0f}km radius)...", flush=True)
            r = requests.get(
                "https://portal.opentopography.org/API/globaldem",
                params={
                    "demtype": "SRTMGL3",
                    "south": south, "north": north, "west": west, "east": east,
                    "outputFormat": "GTiff",
                    "API_Key": OPENTOPO_API_KEY,
                },
                timeout=timeout,
            )
            r.raise_for_status()
            with open(cache_path, "wb") as f:
                f.write(r.content)
            with rasterio.open(cache_path) as src:
                print("[DEM-Live] OpenTopography fetch succeeded, cached.", flush=True)
                elevation = fill_dem_voids(src.read(1).astype(np.float64), nodata_value=src.nodata)  # <-- return path 3/4
                return elevation, [south, west, north, east], str(src.crs), src.transform
        except Exception as e:
            print(f"[DEM-Live] OpenTopography failed ({e}) -- trying Copernicus GLO-30", flush=True)
    else:
        print("[DEM-Live] No OPENTOPO_API_KEY set -- skipping straight to Copernicus GLO-30", flush=True)

    elevation, transform, crs, nodata = _fetch_copernicus_glo30(south, west, north, east)
    elevation = fill_dem_voids(elevation.astype(np.float64), nodata_value=nodata)  # <-- return path 4/4
    with rasterio.open(
        cache_path, "w", driver="GTiff", height=elevation.shape[0], width=elevation.shape[1],
        count=1, dtype=elevation.dtype, crs=crs, transform=transform,
    ) as dst:
        dst.write(elevation, 1)
    print("[DEM-Live] Copernicus GLO-30 fetch succeeded, cached (void-filled).", flush=True)
    return elevation.astype(np.float64), [south, west, north, east], str(crs), transform


def latlon_to_rowcol(transform: Affine, lat: float, lon: float, rows: int, cols: int):
    """
    Convert a real-world (lat, lon) into a (row, col) grid index using the
    DEM's own geographic transform, then clip it safely inside the grid
    (leaving a 1-cell margin, since run_inertial_step reads r-1/r+1 and
    c-1/c+1 neighbors and would go out of bounds right at the edge).
    """
    row, col = rowcol(transform, lon, lat)
    row = int(min(max(row, 1), rows - 2))
    col = int(min(max(col, 1), cols - 2))
    return row, col


if __name__ == "__main__":
    # Self-test: exercise fill_dem_voids() directly against a synthetic
    # grid with injected voids, so this is verifiable OFFLINE without
    # hitting OpenTopography/Copernicus at all.
    test_grid = np.full((20, 20), 50.0)
    test_grid[5:8, 5:8] = np.nan          # a NaN void block
    test_grid[15, 15] = -9999.0           # a sentinel void
    filled = fill_dem_voids(test_grid, nodata_value=-9999.0)
    assert not np.isnan(filled).any(), "fill_dem_voids left NaNs behind!"
    assert not np.any(filled <= _VOID_SENTINEL_FLOOR), "fill_dem_voids left a sentinel behind!"
    assert filled.shape == test_grid.shape
    print(f"Self-test: filled grid min={filled.min():.1f}, max={filled.max():.1f}, shape={filled.shape}")
    print("Self-test passed.")