import hashlib
import math
import os
import numpy as np
import rasterio
import requests
from rasterio.merge import merge
from rasterio.transform import Affine, from_bounds, rowcol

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
    for d in datasets:
        d.close()
    return mosaic[0], out_transform, crs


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
            return src.read(1).astype(np.float64), [south, west, north, east], str(src.crs), src.transform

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
                return src.read(1).astype(np.float64), [south, west, north, east], str(src.crs), src.transform
        except Exception as e:
            print(f"[DEM-Live] OpenTopography failed ({e}) -- trying Copernicus GLO-30", flush=True)
    else:
        print("[DEM-Live] No OPENTOPO_API_KEY set -- skipping straight to Copernicus GLO-30", flush=True)

    elevation, transform, crs = _fetch_copernicus_glo30(south, west, north, east)
    with rasterio.open(
        cache_path, "w", driver="GTiff", height=elevation.shape[0], width=elevation.shape[1],
        count=1, dtype=elevation.dtype, crs=crs, transform=transform,
    ) as dst:
        dst.write(elevation, 1)
    print("[DEM-Live] Copernicus GLO-30 fetch succeeded, cached.", flush=True)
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