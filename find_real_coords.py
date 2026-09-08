import requests
from fetch_osm import _OVERPASS_HEADERS  # reuse the same headers that already work in fetch_osm.py

OVERPASS_URL = "https://overpass-api.de/api/interpreter"

query = """
[out:json][timeout:25];
(
  way["waterway"="dam"](22.75,70.80,22.90,70.95);
  way["landuse"="reservoir"](22.75,70.80,22.90,70.95);
  node["waterway"="dam"](22.75,70.80,22.90,70.95);
);
out center;
"""

r = requests.post(OVERPASS_URL, data={"data": query}, headers=_OVERPASS_HEADERS, timeout=30)
r.raise_for_status()
data = r.json()

if not data["elements"]:
    print("No dam/reservoir features found in this bounding box.")
else:
    for el in data["elements"]:
        if el["type"] == "node":
            lat, lon = el["lat"], el["lon"]
        else:
            lat, lon = el["center"]["lat"], el["center"]["lon"]
        name = el.get("tags", {}).get("name", "(unnamed)")
        print(f"Found: {name} -- lat={lat}, lon={lon}, tags={el.get('tags')}")