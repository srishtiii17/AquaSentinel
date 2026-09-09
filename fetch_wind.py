"""
D1-A deliverable: wind ingestion (worklist item -- 'Wind ingestion (fetch_wind.py)').

WHY THIS FILE EXISTS (Summary.docx "Wind forcing" + sih2.docx fix #2's
sibling formula, ALL_LIST_OF_FORMULAS_TO_BE_USED.docx section C):
physics_engine.py's q_star update needs a wind stress term
    tau_w = rho_air * Cd_wind * |U_w| * U_w
added as an acceleration (tau_w / rho_water) before the friction division.
That requires a wind vector (U_wx, U_wy) in m/s per the simulation's x/y
convention. This module is where that vector comes from.

Produces outputs/wind_{dam_id}_v1.json, matching the "wind_mode default:
'none'" contract from ALL_LIST_OF_FORMULAS_TO_BE_USED.docx section Q:

    {
      "wind_mode": "none" | "uniform",
      "U_wx": float,           # m/s, x-component -- 0.0 when wind_mode == "none"
      "U_wy": float,           # m/s, y-component -- 0.0 when wind_mode == "none"
      "source": "manual" | "open-meteo" | "none",
      "fetched_at_utc": "<iso timestamp>",
      "raw": {...}             # present when source == "open-meteo": the raw
                                # speed_10m (m/s) + direction_10m (deg) this
                                # was derived from, kept for debugging/audit
    }

Per-cell wind GRIDS (wind_mode == "grid") are flagged in the worklist
formula doc as an optional future extension, not required for D1-A --
build_wind_payload() below only emits "none"/"uniform", which is what
D1-B's physics_engine.py patch should accept as a UNIFORM scalar pair,
not an array. If per-cell wind is ever needed, it slots in next to
n_grid.npy (same shape as the DEM) without changing this file's contract
shape for the "uniform" case.

Mirrors the local-first / live-fetch / write-a-versioned-JSON pattern used
by fetch_lulc.py and rasterize_masks.py, so it behaves the same way
operationally.
"""
import json
import os
from datetime import datetime, timezone

import numpy as np
import requests

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_OUTPUTS_DIR = os.path.join(_BASE_DIR, "outputs")
os.makedirs(_OUTPUTS_DIR, exist_ok=True)

# Open-Meteo: free, no API key, no rate-limit key required for the current
# "forecast" endpoint at reasonable request volumes -- matches the
# no-API-key philosophy already used for ESA WorldCover / Copernicus /
# Overpass elsewhere in this codebase.
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def wind_speed_dir_to_components(speed_mps: float, direction_from_deg: float):
    """
    Meteorological wind direction (`direction_from_deg`) is the compass
    bearing the wind is blowing FROM (0=N, 90=E, 180=S, 270=W) -- this is
    what every weather API reports. Our simulation needs the vector the
    wind is blowing TOWARD, in the same (x=east, y=north) sense fetch_dem's
    lat/lon grid uses. Standard conversion:

        U_wx = -speed * sin(direction_from)
        U_wy = -speed * cos(direction_from)

    (the negative sign flips "coming from" into "blowing toward").
    """
    theta = np.radians(direction_from_deg)
    u_wx = -speed_mps * np.sin(theta)
    u_wy = -speed_mps * np.cos(theta)
    return float(u_wx), float(u_wy)


def fetch_wind_live(lat: float, lon: float, timeout: int = 15):
    """
    Live current-conditions wind fetch via Open-Meteo. Returns
    (U_wx, U_wy, raw_dict). Raises on failure -- caller decides fallback,
    same "never silently return fake data" convention as fetch_dem_live()
    and fetch_lulc_live().
    """
    print(f"[Wind-Live] Requesting current wind for ({lat:.4f}, {lon:.4f})...", flush=True)
    r = requests.get(
        OPEN_METEO_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "current": "wind_speed_10m,wind_direction_10m",
            "wind_speed_unit": "ms",
        },
        timeout=timeout,
    )
    r.raise_for_status()
    data = r.json()
    current = data.get("current", {})
    if "wind_speed_10m" not in current or "wind_direction_10m" not in current:
        raise RuntimeError(f"Open-Meteo response missing expected wind fields: {data}")

    speed = float(current["wind_speed_10m"])
    direction = float(current["wind_direction_10m"])
    u_wx, u_wy = wind_speed_dir_to_components(speed, direction)
    print(
        f"[Wind-Live] speed={speed:.1f} m/s, dir_from={direction:.0f}deg "
        f"-> U_wx={u_wx:.2f}, U_wy={u_wy:.2f} m/s",
        flush=True,
    )
    return u_wx, u_wy, {"speed_10m_mps": speed, "direction_10m_deg": direction, "time": current.get("time")}


def build_wind_payload(
    wind_mode: str = "none",
    u_wx: float = 0.0,
    u_wy: float = 0.0,
    source: str = "none",
    raw: dict = None,
) -> dict:
    """Assembles the wind_{dam_id}_v1.json contract dict (does not write to disk --
    see write_wind_payload() for that)."""
    payload = {
        "wind_mode": wind_mode,
        "U_wx": float(u_wx),
        "U_wy": float(u_wy),
        "source": source,
        "fetched_at_utc": _utc_now_iso(),
    }
    if raw is not None:
        payload["raw"] = raw
    return payload


def write_wind_payload(dam_id: str, payload: dict) -> str:
    out_path = os.path.join(_OUTPUTS_DIR, f"wind_{dam_id}_v1.json")
    with open(out_path, "w") as f:
        json.dump(payload, f, indent=2)
    print(f"[Wind] Saved {out_path}", flush=True)
    return out_path


def fetch_wind_dataset(dam_id: str = "khadakwasla") -> dict:
    """
    Local-first read, mirroring fetch_lulc_dataset()'s pattern: if
    outputs/wind_{dam_id}_v1.json already exists (from a prior manual or
    live run), load it. Otherwise return the safe "none" default rather
    than raising -- wind is optional forcing, unlike DEM/LULC which are
    required, so a missing wind file should never block a simulation.
    """
    wind_path = os.path.join(_OUTPUTS_DIR, f"wind_{dam_id}_v1.json")
    if os.path.exists(wind_path):
        print(f"[Wind] Loading cached wind config for dam: {dam_id}", flush=True)
        with open(wind_path) as f:
            return json.load(f)
    print(f"[Wind] No wind file at '{wind_path}' -- defaulting to wind_mode='none'.", flush=True)
    return build_wind_payload(wind_mode="none", source="none")


def ingest_wind_for_dam(dam_id: str, lat: float, lon: float, manual_speed_mps: float = None,
                         manual_direction_from_deg: float = None) -> dict:
    """
    THE integration point D1-B/main.py can call (or just read the JSON this
    writes, via fetch_wind_dataset()). Three ways to end up with a wind
    config, tried in order:

      1. Manual override -- caller supplies a known speed+direction (e.g.
         from a forecast bulletin a district officer types in). Highest
         priority since a human-provided forecast for the actual event
         beats a generic live API snapshot.
      2. Live fetch -- Open-Meteo current conditions at the dam's lat/lon.
      3. Fallback -- wind_mode="none" (U=0,0), so a live-fetch failure
         degrades gracefully to "no wind" rather than blocking the whole
         pipeline the way a missing DEM would.
    """
    if manual_speed_mps is not None and manual_direction_from_deg is not None:
        u_wx, u_wy = wind_speed_dir_to_components(manual_speed_mps, manual_direction_from_deg)
        payload = build_wind_payload(
            wind_mode="uniform", u_wx=u_wx, u_wy=u_wy, source="manual",
            raw={"speed_10m_mps": manual_speed_mps, "direction_10m_deg": manual_direction_from_deg},
        )
        write_wind_payload(dam_id, payload)
        return payload

    try:
        u_wx, u_wy, raw = fetch_wind_live(lat=lat, lon=lon)
        payload = build_wind_payload(wind_mode="uniform", u_wx=u_wx, u_wy=u_wy, source="open-meteo", raw=raw)
    except Exception as e:
        print(f"[Wind-Live Warning] {e} -- falling back to wind_mode='none'", flush=True)
        payload = build_wind_payload(wind_mode="none", source="none")

    write_wind_payload(dam_id, payload)
    return payload


if __name__ == "__main__":
    # Self-test: exercise the pure-math conversion offline (always
    # runnable), then attempt the live Open-Meteo path (needs internet;
    # this sandbox's network allowlist doesn't include api.open-meteo.com,
    # same limitation fetch_lulc.py's WorldCover self-test hit -- run this
    # yourself on a machine with normal internet access).
    from dam_config import DAMS

    # 1) Offline math check: a wind blowing FROM the north (dir=0) should
    # point straight south, i.e. U_wx=0, U_wy negative.
    u_wx, u_wy = wind_speed_dir_to_components(speed_mps=10.0, direction_from_deg=0.0)
    assert abs(u_wx) < 1e-9 and u_wy < 0, f"North wind should give U_wx~0, U_wy<0, got ({u_wx}, {u_wy})"
    print(f"Offline conversion check passed: north wind (10 m/s) -> U_wx={u_wx:.3f}, U_wy={u_wy:.3f}")

    # 2) Manual-override path (no network needed).
    dam_id = "khadakwasla"
    manual_payload = ingest_wind_for_dam(
        dam_id=dam_id, lat=DAMS[dam_id]["center"][0], lon=DAMS[dam_id]["center"][1],
        manual_speed_mps=8.0, manual_direction_from_deg=225.0,
    )
    assert manual_payload["wind_mode"] == "uniform" and manual_payload["source"] == "manual"
    print(f"Manual-override payload: {manual_payload}")

    # 3) Live path -- best-effort, expected to fail in network-restricted sandboxes.
    try:
        live_payload = ingest_wind_for_dam(dam_id=dam_id, lat=DAMS[dam_id]["center"][0], lon=DAMS[dam_id]["center"][1])
        print(f"Live payload: {live_payload}")
    except Exception as e:
        print(f"[Info] Live fetch path raised unexpectedly (should have been caught internally): {e}")

    print("Self-test passed.")