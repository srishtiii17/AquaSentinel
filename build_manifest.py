"""
D1-A deliverable: manifest + schema (worklist item -- 'Manifest + schema
(domain1_ready_{damid}_v1.json, schema/, config/simulation_config.json)').

THE handoff artifact: run this LAST, after fetch_dem/fetch_lulc/
rasterize_masks/fetch_wind/breach_params have all produced their outputs
for a given dam, and it writes outputs/domain1_ready_{dam_id}_v1.json --
a single manifest listing every file D1-B needs plus the sim_options
(dx, dt_max, cfl, target_minutes) pulled from config/simulation_config.json.

Per Summary.docx's role-split plan: "Domain-1 must produce a readiness
manifest: outputs/domain1_ready_{damid}_v1.json listing files and
transforms." D1-B's acceptance criterion is "manifest JSON exists and
references files; D1-B can load those files and run a one-step solver
test with mocked small dt" -- this script is what produces that file.

Does NOT run the individual fetchers itself (deliberately) -- it expects
you've already run fetch_dem_dataset/fetch_lulc_live/rasterize_masks/
ingest_wind_for_dam/build_multi_segment_breach for this dam_id and just
checks + records what landed on disk. This keeps it fast to re-run and
means a manifest failure tells you exactly which upstream step didn't run,
rather than silently re-triggering a slow live fetch.
"""
import json
import os

import numpy as np

from dam_config import DAMS
from fetch_dem import fetch_dem_dataset

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_OUTPUTS_DIR = os.path.join(_BASE_DIR, "outputs")
_CONFIG_PATH = os.path.join(_BASE_DIR, "config", "simulation_config.json")
os.makedirs(_OUTPUTS_DIR, exist_ok=True)


def _load_sim_options():
    with open(_CONFIG_PATH) as f:
        cfg = json.load(f)
    return {
        "dx_default_m": cfg["physics"]["dx_default_m"],
        "dt_max_s": cfg["physics"]["dt_max_s"],
        "cfl": cfg["physics"]["cfl"],
        "target_minutes": cfg["sim_options_default"]["target_minutes"],
        "transport_stride": cfg["sim_options_default"]["transport_stride"],
        "n_source_default": cfg["physics"]["n_source_default"],
        "wind_mode_default": cfg["physics"]["wind_mode_default"],
    }


def _check(path: str, required: bool = True):
    exists = os.path.exists(path)
    if required and not exists:
        print(f"[Manifest WARNING] Expected file missing: {path}", flush=True)
    # Always emit forward-slash paths in the manifest, regardless of what
    # OS generated it -- os.path.relpath() returns backslashes on Windows,
    # which silently breaks path-joining on whoever's machine (D1-B, CI,
    # a teammate) doesn't happen to also be on Windows.
    rel_path = os.path.relpath(path, _BASE_DIR).replace(os.sep, "/")
    return {"path": rel_path, "exists": exists}


def build_manifest(dam_id: str) -> dict:
    if dam_id not in DAMS:
        raise ValueError(f"Unknown dam_id '{dam_id}' -- add it to dam_config.py first")

    # Confirm the DEM itself loads and grab its shape -- every other
    # per-cell array (n_grid, masks) must match this shape exactly, so we
    # record it here as the one source of truth D1-B checks everything
    # else against.
    elevation_grid, bbox, crs, transform = fetch_dem_dataset(dam_id=dam_id)
    dem_shape = list(elevation_grid.shape)

    n_grid_check = _check(os.path.join(_OUTPUTS_DIR, f"n_grid_{dam_id}_v1.npy"), required=False)
    building_mask_check = _check(os.path.join(_OUTPUTS_DIR, f"building_mask_{dam_id}_v1.npy"), required=False)
    river_mask_check = _check(os.path.join(_OUTPUTS_DIR, f"river_mask_{dam_id}_v1.npy"), required=False)
    wind_check = _check(os.path.join(_OUTPUTS_DIR, f"wind_{dam_id}_v1.json"), required=False)
    breach_check = _check(os.path.join(_OUTPUTS_DIR, f"breach_params_{dam_id}_v1.json"), required=False)

    # n_grid.npy is currently only produced if someone has explicitly
    # called build_n_grid() and saved it -- fetch_lulc.py's own __main__
    # self-test doesn't persist to outputs/ today (see HANDOFF note). Flag
    # this clearly rather than silently reporting "ready" when it isn't.
    dem_files_note = (
        "fetch_dem.py doesn't currently persist outputs/dem_{dam_id}_v1.npy "
        "to disk -- D1-B calls fetch_dem_dataset(dam_id) directly instead, "
        "which is why this manifest doesn't list a dem .npy path. This is "
        "intentional (avoids duplicating the datasets/{dam_id}/dem.tif that "
        "already exists), not a gap."
    )

    manifest = {
        "contract_version": "1.0.0",
        "dam_id": dam_id,
        "dam_name": DAMS[dam_id]["name"],
        "dem": {
            "source": "fetch_dem.fetch_dem_dataset() / fetch_dem_live()",
            "shape": dem_shape,
            "crs": crs,
            "bbox": bbox,
            "note": dem_files_note,
        },
        "n_grid": n_grid_check,
        "building_mask": building_mask_check,
        "river_mask": river_mask_check,
        "wind": wind_check,
        "breach_params": breach_check,
        "sim_options": _load_sim_options(),
        "schema_path": os.path.relpath(
            os.path.join(_BASE_DIR, "schema", "simulate_v1_schema.json"), _BASE_DIR
        ).replace(os.sep, "/"),
    }

    all_optional_present = all(
        c["exists"] for c in (n_grid_check, building_mask_check, river_mask_check, wind_check, breach_check)
    )
    manifest["all_d1a_outputs_present"] = all_optional_present
    if not all_optional_present:
        missing = [
            name for name, c in [
                ("n_grid", n_grid_check), ("building_mask", building_mask_check),
                ("river_mask", river_mask_check), ("wind", wind_check), ("breach_params", breach_check),
            ] if not c["exists"]
        ]
        print(
            f"[Manifest] Note: {missing} not found in outputs/ yet for dam_id='{dam_id}'. "
            f"The manifest is still written -- D1-B can see exactly what's ready vs. pending. "
            f"Run the corresponding fetch_lulc.py / rasterize_masks.py / fetch_wind.py / "
            f"breach_params.py self-tests (with dam_id='{dam_id}') to produce them.",
            flush=True,
        )

    return manifest


def write_manifest(dam_id: str, manifest: dict) -> str:
    out_path = os.path.join(_OUTPUTS_DIR, f"domain1_ready_{dam_id}_v1.json")
    with open(out_path, "w") as f:
        json.dump(manifest, f, indent=2)
    print(f"[Manifest] Saved {out_path}", flush=True)
    return out_path


if __name__ == "__main__":
    dam_id = "khadakwasla"
    manifest = build_manifest(dam_id)
    print(json.dumps(manifest, indent=2))
    write_manifest(dam_id, manifest)
    print(
        "Self-test passed."
        if manifest["dem"]["shape"][0] > 0
        else "WARNING: DEM shape looks wrong."
    )