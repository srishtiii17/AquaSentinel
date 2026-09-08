import json
import requests

BASE_URL = "http://127.0.0.1:8000"


def to_settlements(villages):
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": v.get("name"), "population": v.get("population")},
                "geometry": {"type": "Point", "coordinates": [v["lon"], v["lat"]]},
            }
            for v in villages
        ],
    }


def to_facilities(shelters):
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "amenity": s.get("facility_type") or s.get("type") or "shelter",
                    "name": s.get("name"),
                },
                "geometry": {"type": "Point", "coordinates": [s["lon"], s["lat"]]},
            }
            for s in shelters
        ],
    }


def to_roads(roads_geojson):
    features = []
    for f in roads_geojson.get("features", []):
        props = f.get("properties", {})
        name = props.get("name") or props.get("highway") or f"Road {props.get('edge_id', '')}"
        features.append({
            "type": "Feature",
            "properties": {"name": name},
            "geometry": f["geometry"],
        })
    return {"type": "FeatureCollection", "features": features}


def to_domain2_format(sim_response):
    return {
        "flood_timeseries": [
            {
                "timestep_min": t["timestep_min"],
                "depth_grid": t["depth_grid"],
                "velocity_grid": t["velocity_grid"],
                "bounds": t["bounds"],
            }
            for t in sim_response["flood_timeseries"]
        ],
        "osm_layers": {
            "settlements": to_settlements(sim_response["villages"]),
            "facilities": to_facilities(sim_response["shelters"]),
            "roads": to_roads(sim_response["roads_geojson"]),
        },
    }


if __name__ == "__main__":
    dam_ids = ["bhakra", "hirakud", "khadakwasla"]

    for dam_id in dam_ids:
        print(f"\n=== Exporting {dam_id} ===")
        payload = {
            "dam_id": dam_id,
            "breach_width_m": 100,
            "volume_m3": 1e8,
            "use_live_data": False,
        }
        try:
            r = requests.post(f"{BASE_URL}/simulate", json=payload, timeout=180)
            r.raise_for_status()

            reshaped = to_domain2_format(r.json())

            out_path = f"domain2_output_{dam_id}.json"
            with open(out_path, "w") as f:
                json.dump(reshaped, f, indent=2)

            print(f"Saved {out_path}")
            print("  villages -> settlements:", len(reshaped["osm_layers"]["settlements"]["features"]))
            print("  shelters -> facilities:", len(reshaped["osm_layers"]["facilities"]["features"]))
            print("  roads:", len(reshaped["osm_layers"]["roads"]["features"]))
            print("  flood timesteps:", len(reshaped["flood_timeseries"]))
        except Exception as e:
            print(f"FAILED for {dam_id}: {e}")

    print("\nDone -- 3 separate files ready to hand to Domain 2.")