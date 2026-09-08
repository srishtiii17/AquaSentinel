import json
import os
import hashlib
import requests

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_BASE_DIR, "cache")
os.makedirs(_CACHE_DIR, exist_ok=True)

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",       # primary
    "https://overpass.kumi.systems/api/interpreter", # mirror -- tried if the primary rejects/errors
]

# The free Overpass servers frequently reject requests that use the default
# python-requests User-Agent (e.g. "python-requests/2.31") with a 406 --
# their rate-limiter treats an unidentified client as likely bot traffic.
# Sending a real identifying User-Agent, as their own usage policy asks
# API consumers to do, fixes this.
_OVERPASS_HEADERS = {
    "User-Agent": "AquaSentinel-SIH26161/1.0 (Team Pineapples, VIT Vellore)",
    "Accept": "application/json",
}


def fetch_osm_dataset(dam_id: str = "khadakwasla", bbox: list = None):
    osm_path = os.path.join(_BASE_DIR, "datasets", dam_id, "osm.json")

    if os.path.exists(osm_path):
        print(f"[OSM] Loading real/local spatial dataset for dam: {dam_id}", flush=True)
        with open(osm_path, "r") as f:
            data = json.load(f)
            return (
                data.get("roads_geojson", {}),
                data.get("villages", []),
                data.get("shelters", []),
            )

    print(
        f"[OSM Warning] No dataset found at '{osm_path}'. Using local structured fallback.",
        flush=True,
    )
    south, west, north, east = (
        bbox[0] if bbox else 22.6,
        bbox[1] if bbox else 70.7,
        bbox[2] if bbox else 22.9,
        bbox[3] if bbox else 71.0,
    )

    roads_geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [round(west + 0.05, 4), round(south + 0.05, 4)],
                        [round(east - 0.05, 4), round(north - 0.05, 4)],
                    ],
                },
                "properties": {"edge_id": "main_road_1"},
            }
        ],
    }
    villages = [
        {
            "name": f"{dam_id.capitalize()} Town Centre",
            "lat": round((south + north) / 2, 4),
            "lon": round((west + east) / 2, 4),
            "population": 15000,
        }
    ]
    shelters = [
        {
            "name": "Central High School Shelter",
            "lat": round(north - 0.02, 4),
            "lon": round(east - 0.02, 4),
        }
    ]

    return roads_geojson, villages, shelters


def _cache_key(south, west, north, east) -> str:
    s = f"{south:.4f}_{west:.4f}_{north:.4f}_{east:.4f}"
    return hashlib.md5(s.encode()).hexdigest()


def fetch_osm_live(bbox: list, timeout: int = 40):
    """
    Part 1.3 of the spec: fetch_osm_data(bbox) -> (roads_gdf, settlements_gdf, facilities_gdf)

    Real query against the public Overpass API for roads (highway=*),
    settlements (place=village/town/city), and critical facilities
    (amenity=hospital/school -- these double as evacuation shelters).
    Cached by bbox hash exactly like the DEM fetch, so re-running the same
    area doesn't hammer the public Overpass server or wait 10-40s again.
    """
    south, west, north, east = bbox
    cache_path = os.path.join(_CACHE_DIR, f"osm_{_cache_key(south, west, north, east)}.json")

    if os.path.exists(cache_path):
        print("[OSM-Live] Cache hit", flush=True)
        with open(cache_path) as f:
            data = json.load(f)
        return data["roads_geojson"], data["villages"], data["shelters"]

    # Restricted to real, drivable road classes -- the original
    # `["highway"]` with no filter matches EVERY tagged way, including
    # footpaths, driveways, and farm tracks. Over a real ~30km-wide area
    # (not the tiny synthetic demo bbox) that can be tens of thousands of
    # features and take minutes, or hit Overpass's own server-side
    # timeout. Evacuation routing only cares about roads someone could
    # actually drive/be routed along anyway.
    query = f"""
    [out:json][timeout:{timeout}];
    (
      way["highway"~"motorway|trunk|primary|secondary|tertiary|residential|unclassified"]({south},{west},{north},{east});
      node["place"~"village|town|city"]({south},{west},{north},{east});
      node["amenity"~"hospital|school"]({south},{west},{north},{east});
    );
    out body geom;
    """
    print("[OSM-Live] Querying Overpass API...", flush=True)
    r = None
    last_err = None
    for url in OVERPASS_URLS:
        try:
            r = requests.post(url, data={"data": query}, headers=_OVERPASS_HEADERS, timeout=timeout)
            r.raise_for_status()
            print(f"[OSM-Live]   succeeded via {url}", flush=True)
            break
        except Exception as e:
            last_err = e
            print(f"[OSM-Live]   {url} failed ({e}) -- trying next mirror if any", flush=True)
            r = None
    if r is None:
        raise last_err
    data = r.json()

    roads_features, villages, shelters = [], [], []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if el["type"] == "way" and "geometry" in el:
            coords = [[pt["lon"], pt["lat"]] for pt in el["geometry"]]
            roads_features.append({
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords},
                "properties": {"edge_id": el.get("id"), "highway": tags.get("highway")},
            })
        elif el["type"] == "node" and tags.get("place") in ("village", "town", "city"):
            pop_raw = str(tags.get("population", "")).replace(",", "").strip()
            if pop_raw.isdigit():
                population = int(pop_raw)
            else:
                # OSM frequently omits population -- 0 would make a real
                # village look like nobody lives there in any risk-scoring
                # step downstream. Fall back to a rough order-of-magnitude
                # estimate by place type instead of silently zeroing it.
                population = {"city": 100000, "town": 20000, "village": 3000}.get(
                    tags.get("place"), 1000
                )
            villages.append({
                "name": tags.get("name") or f"Unnamed settlement ({el['lat']:.4f}, {el['lon']:.4f})",
                "lat": el["lat"], "lon": el["lon"],
                "population": population,
            })
        elif el["type"] == "node" and tags.get("amenity") in ("hospital", "school"):
            shelters.append({
                "name": tags.get("name", f"{tags.get('amenity').title()} {el['id']}"),
                "lat": el["lat"], "lon": el["lon"],
                "facility_type": tags.get("amenity"),
            })

    roads_geojson = {"type": "FeatureCollection", "features": roads_features}
    with open(cache_path, "w") as f:
        json.dump({"roads_geojson": roads_geojson, "villages": villages, "shelters": shelters}, f)

    if not villages:
        raise RuntimeError(
            "No settlement nodes found in this bbox via OSM -- area may be "
            "too sparsely mapped for a meaningful demo."
        )

    print(f"[OSM-Live] Got {len(roads_features)} roads, {len(villages)} villages, {len(shelters)} facilities", flush=True)
    return roads_geojson, villages, shelters

def geocode_place(query: str, timeout: int = 15):
    """
    Part of the 'any river' claim in the spec: turn a typed dam/place name
    into (lat, lon) using Nominatim, OSM's free geocoder. No API key, but
    their usage policy requires a real identifying User-Agent (we already
    have one for Overpass) and asks for no more than ~1 request/sec.
    """
    r = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        headers=_OVERPASS_HEADERS,
        timeout=timeout,
    )
    r.raise_for_status()
    results = r.json()
    if not results:
        raise ValueError(f"No location found for '{query}'")
    return float(results[0]["lat"]), float(results[0]["lon"]), results[0].get("display_name", query)