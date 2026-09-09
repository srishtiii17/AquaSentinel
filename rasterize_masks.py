"""
D1-A deliverable: building_mask.npy / river_mask.npy (worklist item #3).

WHY THIS FILE EXISTS (sih2.docx fix #2, second half + fix #5):
fetch_lulc.py's n_grid is built from 10m ESA WorldCover pixels, which can
misclassify a narrow river channel or a single building. This module
pulls real building footprints and waterway geometries from OSM (same
Overpass source fetch_osm.py already uses for roads/villages) and
rasterizes them directly onto the DEM's own grid, so:
  - river_mask[r, c]    == True where a real river channel occupies cell (r, c)
  - building_mask[r, c] == True where a real building footprint occupies cell (r, c)

These feed straight into fetch_lulc.py's apply_channel_and_urban_overrides(),
which was already written to accept exactly this shape/dtype -- no changes
needed there.

Does NOT touch physics_engine.py or main.py -- same boundary as fetch_lulc.py.
"""
import hashlib
import os

import numpy as np
import rasterio.features
from shapely.geometry import LineString, Polygon
import requests

from fetch_osm import _OVERPASS_HEADERS, OVERPASS_URLS  # reuse, don't duplicate

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_BASE_DIR, "cache")
_OUTPUTS_DIR = os.path.join(_BASE_DIR, "outputs")
os.makedirs(_CACHE_DIR, exist_ok=True)
os.makedirs(_OUTPUTS_DIR, exist_ok=True)


def _cache_key(south, west, north, east, rows, cols) -> str:
    # Masks depend on the DEM's grid shape too, not just the bbox -- a
    # different dx (and therefore different rows/cols for the same area)
    # needs a different rasterization, so it must be part of the key.
    s = f"masks_{south:.4f}_{west:.4f}_{north:.4f}_{east:.4f}_{rows}x{cols}"
    return hashlib.md5(s.encode()).hexdigest()


def fetch_building_and_river_geometries(bbox: list, timeout: int = 40):
    """
    Separate Overpass query from fetch_osm_live()'s -- deliberately NOT
    merged into that function, so fetch_osm.py's existing 3-value return
    signature (which main.py already unpacks) never changes.

    Returns (building_polygons, river_lines) as lists of shapely geometries
    in (lon, lat) order, i.e. still in the DEM's geographic CRS (EPSG:4326)
    -- rasterize_masks() below handles the reprojection onto the DEM grid.
    """
    south, west, north, east = bbox
    query = f"""
    [out:json][timeout:{timeout}];
    (
      way["building"]({south},{west},{north},{east});
      way["waterway"~"river|canal|stream"]({south},{west},{north},{east});
    );
    out body geom;
    """
    print("[Masks-Live] Querying Overpass API for buildings + waterways...", flush=True)
    r, last_err = None, None
    for url in OVERPASS_URLS:
        try:
            r = requests.post(url, data={"data": query}, headers=_OVERPASS_HEADERS, timeout=timeout)
            r.raise_for_status()
            print(f"[Masks-Live]   succeeded via {url}", flush=True)
            break
        except Exception as e:
            last_err = e
            print(f"[Masks-Live]   {url} failed ({e}) -- trying next mirror if any", flush=True)
            r = None
    if r is None:
        raise last_err
    data = r.json()

    building_polygons, river_lines = [], []
    for el in data.get("elements", []):
        if el["type"] != "way" or "geometry" not in el:
            continue
        coords = [(pt["lon"], pt["lat"]) for pt in el["geometry"]]
        if len(coords) < 2:
            continue
        tags = el.get("tags", {})
        if "building" in tags:
            # OSM building ways are closed rings (first node == last node).
            # Skip malformed/unclosed ones rather than let Polygon() raise
            # and kill the whole fetch over one bad feature.
            if len(coords) >= 4 and coords[0] == coords[-1]:
                try:
                    building_polygons.append(Polygon(coords))
                except Exception:
                    continue
        elif "waterway" in tags:
            try:
                river_lines.append(LineString(coords))
            except Exception:
                continue

    print(f"[Masks-Live] Got {len(building_polygons)} buildings, {len(river_lines)} river segments", flush=True)
    return building_polygons, river_lines


def rasterize_masks(bbox: list, dem_shape: tuple, dem_transform, dam_id: str = None):
    """
    THE integration point: fetch + rasterize + cache, returns
    (building_mask, river_mask) as boolean arrays of shape == dem_shape,
    aligned to the DEM via dem_transform (the SAME Affine transform
    fetch_dem_live/fetch_dem_dataset already returns -- pass it straight
    through, no reprojection needed since Overpass geometry is already
    EPSG:4326 lon/lat, same as the DEM transform's CRS).

    If dam_id is given, also writes outputs/building_mask_{dam_id}_v1.npy
    and outputs/river_mask_{dam_id}_v1.npy per the manifest naming
    convention from the original work-split plan.
    """
    south, west, north, east = bbox
    rows, cols = dem_shape
    cache_path = os.path.join(_CACHE_DIR, f"{_cache_key(south, west, north, east, rows, cols)}.npz")

    if os.path.exists(cache_path):
        print("[Masks] Cache hit", flush=True)
        cached = np.load(cache_path)
        building_mask, river_mask = cached["building_mask"], cached["river_mask"]
    else:
        building_polygons, river_lines = fetch_building_and_river_geometries(bbox)

        building_mask = np.zeros(dem_shape, dtype=bool)
        if building_polygons:
            building_mask = rasterio.features.rasterize(
                [(geom, 1) for geom in building_polygons],
                out_shape=dem_shape,
                transform=dem_transform,
                fill=0,
                dtype=np.uint8,
            ).astype(bool)

        river_mask = np.zeros(dem_shape, dtype=bool)
        if river_lines:
            # all_touched=True: a river LINE has zero area, so without
            # this flag rasterize() would only burn cells whose CENTER
            # falls exactly on the line -- almost none, for a 1D feature
            # over a coarse grid. all_touched marks every cell the line
            # geometrically crosses, giving a ~1-cell-wide channel, which
            # is the right granularity at dx=30m per sih2.docx fix #5.
            river_mask = rasterio.features.rasterize(
                [(geom, 1) for geom in river_lines],
                out_shape=dem_shape,
                transform=dem_transform,
                fill=0,
                dtype=np.uint8,
                all_touched=True,
            ).astype(bool)

        np.savez(cache_path, building_mask=building_mask, river_mask=river_mask)
        print(f"[Masks] Rasterized: {building_mask.sum()} building cells, {river_mask.sum()} river cells (of {rows*cols} total)", flush=True)

    if dam_id:
        np.save(os.path.join(_OUTPUTS_DIR, f"building_mask_{dam_id}_v1.npy"), building_mask)
        np.save(os.path.join(_OUTPUTS_DIR, f"river_mask_{dam_id}_v1.npy"), river_mask)
        print(f"[Masks] Saved outputs/building_mask_{dam_id}_v1.npy, outputs/river_mask_{dam_id}_v1.npy", flush=True)

    return building_mask, river_mask


if __name__ == "__main__":
    # Self-test: needs a real DEM to get a real shape+transform from --
    # reuses fetch_dem_dataset() so this works OFFLINE for khadakwasla
    # (which already has datasets/khadakwasla/dem.tif), and only needs
    # live internet for the Overpass building/river query itself.
    from dam_config import DAMS
    from fetch_dem import fetch_dem_dataset

    dam_id = "khadakwasla"
    bbox = DAMS[dam_id]["bbox"]

    elevation_grid, _, _, dem_transform = fetch_dem_dataset(dam_id=dam_id)
    print(f"Self-test: DEM shape={elevation_grid.shape} for {dam_id}")

    building_mask, river_mask = rasterize_masks(
        bbox=bbox, dem_shape=elevation_grid.shape, dem_transform=dem_transform, dam_id=dam_id,
    )
    assert building_mask.shape == elevation_grid.shape
    assert river_mask.shape == elevation_grid.shape
    print(f"building_mask: {building_mask.sum()} cells True")
    print(f"river_mask: {river_mask.sum()} cells True")
    print("Self-test passed." if (building_mask.sum() + river_mask.sum()) > 0 else
          "WARNING: both masks are all-False -- check bbox actually contains mapped buildings/waterways.")
