"""
D1-A deliverable: breach parameter stub (worklist item -- 'Breach parameter
stub (breach_params.py, multi-segment)').

WHY THIS FILE EXISTS (sih2.docx fix #1 + Summary.docx "Breach-size and
formation-time formulas"):

Machchhu-II/Morbi (1979) failed on BOTH sides of the central masonry
spillway at once. A single-segment Froehlich breach badly underestimated
the real event (calculated ~592m vs. actual 1,127m -- see
1788932601659_image.png / sih2.docx fix #1). This module:

  1. Computes the Froehlich (2008) average breach width (B_avg) and
     formation time (t_f) from reservoir volume + breach height, per the
     functional form in Summary.docx / ALL_LIST_OF_FORMULAS_TO_BE_USED.docx
     section D.
  2. Splits that total width across N independent embankment segments
     (left/right of a spillway, by default an even split) instead of
     forcing it all through one point -- the multi-segment fix #1 asks for.
  3. Emits a "trigger" block describing WHEN the breach should start:
     reservoir water-surface elevation exceeding dam crest elevation,
     instead of a hardcoded start time (sih2.docx fix #1, second half).

!! COEFFICIENT WARNING -- READ BEFORE TRUSTING NUMBERS FOR JUDGING !!
Froehlich (2008)'s exact Cb/beta/Cf coefficients depend on a lookup table
(overtopping vs. piping, low/high failure-mode variants) that isn't fully
reproduced in Summary.docx -- it explicitly says: "if you lack those table
numbers, use K=1 and treat B_avg as uncertain and sample." The constants in
FROEHLICH_DEFAULTS below are placeholders in the RIGHT FUNCTIONAL FORM
(B_avg = Cb * V_w^0.32 * h_b^beta, t_f = Cf * sqrt(V_w / (g * h_b^2))), not
verified literature constants -- override them in
config/simulation_config.json["breach"]["froehlich"] once whoever owns the
Froehlich reference table gives you the real numbers. This mirrors the same
honesty Summary.docx itself uses ("use whatever coefficient from Froehlich
you have in your references; otherwise use the above shape and sample the
factor in ensembles").

Does NOT touch physics_engine.py or main.py -- run_simulation() currently
only accepts one scalar breach_width_m at a single (breach_r, breach_c);
wiring multi-segment injection (multiple breach_cols slices, each fed by
its own segment's width/duration) into the solver is D1-B's job, see
HANDOFF_D1A_TO_D1B.md.
"""
import json
import os

import numpy as np

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_OUTPUTS_DIR = os.path.join(_BASE_DIR, "outputs")
_CONFIG_PATH = os.path.join(_BASE_DIR, "config", "simulation_config.json")
os.makedirs(_OUTPUTS_DIR, exist_ok=True)

G = 9.81

# See the coefficient warning in the module docstring -- these are
# placeholders in the correct functional shape, not verified Froehlich
# (2008) table values. Override via config/simulation_config.json.
FROEHLICH_DEFAULTS = {
    "overtopping": {"Cb": 1.0, "beta": 0.19, "Cf": 0.0179},
    "piping":      {"Cb": 1.4, "beta": 0.19, "Cf": 0.0179},
}


def _load_froehlich_coeffs(dam_type: str) -> dict:
    """Config override wins if present; otherwise the documented placeholder."""
    if os.path.exists(_CONFIG_PATH):
        try:
            with open(_CONFIG_PATH) as f:
                cfg = json.load(f)
            override = cfg.get("breach", {}).get("froehlich", {}).get(dam_type)
            if override:
                return override
        except Exception as e:
            print(f"[Breach] Could not read {_CONFIG_PATH} ({e}) -- using built-in defaults", flush=True)
    if dam_type not in FROEHLICH_DEFAULTS:
        raise ValueError(f"Unknown dam_type '{dam_type}' -- expected 'overtopping' or 'piping'")
    print(
        "[Breach WARNING] Using PLACEHOLDER Froehlich coefficients (correct "
        "functional form, unverified constants) -- do not trust B_avg/t_f "
        "numbers for judging until config/simulation_config.json['breach']"
        "['froehlich'] is filled in with the real table values. See the "
        "coefficient warning at the top of breach_params.py.",
        flush=True,
    )
    return FROEHLICH_DEFAULTS[dam_type]


def froehlich_breach(volume_m3: float, height_breach_m: float, dam_type: str = "overtopping"):
    """
    B_avg = Cb * V_w^0.32 * h_b^beta          (Summary.docx section "Breach-size...")
    t_f   = Cf * sqrt( V_w / (g * h_b^2) )    (same section)

    Returns (B_avg_m, t_f_s). Both are point estimates -- Summary.docx's
    own uncertainty guidance (+/-20-50% ensemble sampling) applies on top
    of this if you're doing probabilistic runs; this function just gives
    the central estimate.
    """
    if volume_m3 <= 0 or height_breach_m <= 0:
        raise ValueError("volume_m3 and height_breach_m must both be positive")

    coeffs = _load_froehlich_coeffs(dam_type)
    Cb, beta, Cf = coeffs["Cb"], coeffs["beta"], coeffs["Cf"]

    B_avg = Cb * (volume_m3 ** 0.32) * (height_breach_m ** beta)
    t_f = Cf * np.sqrt(volume_m3 / (G * height_breach_m ** 2))
    return float(B_avg), float(t_f)


def build_multi_segment_breach(
    volume_m3: float,
    height_breach_m: float,
    dam_crest_elevation_m: float,
    dam_type: str = "overtopping",
    n_segments: int = 2,
    segment_split=None,
    reservoir_normal_elevation_m: float = None,
):
    """
    THE integration point D1-B needs.

    n_segments/segment_split let you model an asymmetric multi-point
    failure like Machchhu-II (segment_split=[0.55, 0.45] for a slightly
    uneven left/right split, or the default even split if you don't have
    a documented asymmetry to justify one).

    The "trigger" block is descriptive only: it tells D1-B's solver loop
    WHEN to start feeding water in (reservoir level >= crest elevation)
    instead of a hardcoded start_time_s. Actually tracking reservoir level
    against this threshold during the simulation loop -- and switching the
    breach on when it's crossed -- is D1-B's runtime logic (see
    HANDOFF_D1A_TO_D1B.md); this file only supplies the parameters.
    """
    if n_segments < 1:
        raise ValueError("n_segments must be >= 1")
    if segment_split is None:
        segment_split = [1.0 / n_segments] * n_segments
    if len(segment_split) != n_segments:
        raise ValueError(f"segment_split has {len(segment_split)} entries, expected {n_segments}")
    if not np.isclose(sum(segment_split), 1.0, atol=1e-6):
        raise ValueError(f"segment_split must sum to 1.0, got {sum(segment_split)}")

    B_avg, t_f = froehlich_breach(volume_m3, height_breach_m, dam_type)

    segments = []
    for i, frac in enumerate(segment_split):
        segments.append({
            "segment_id": i,
            "label": "left" if (i == 0 and n_segments == 2) else ("right" if (i == 1 and n_segments == 2) else f"segment_{i}"),
            "width_m": float(B_avg * frac),
            "formation_time_s": float(t_f),   # same t_f for all segments -- a documented
                                               # simplification; independent per-segment
                                               # timing would need separate volume/height
                                               # inputs per segment, which the current
                                               # spec doesn't provide.
            "width_fraction": float(frac),
        })

    return {
        "dam_type": dam_type,
        "volume_m3": float(volume_m3),
        "height_breach_m": float(height_breach_m),
        "B_avg_total_m": B_avg,
        "t_f_s": t_f,
        "n_segments": n_segments,
        "segments": segments,
        "trigger": {
            "mode": "reservoir_level",
            "dam_crest_elevation_m": float(dam_crest_elevation_m),
            "reservoir_normal_elevation_m": (
                float(reservoir_normal_elevation_m) if reservoir_normal_elevation_m is not None else None
            ),
            "note": (
                "Breach activates when the running reservoir water-surface "
                "elevation >= dam_crest_elevation_m, replacing a hardcoded "
                "start_time_s (sih2.docx fix #1). D1-B implements the "
                "runtime check; this is the threshold value only."
            ),
        },
    }


def write_breach_params(dam_id: str, params: dict) -> str:
    out_path = os.path.join(_OUTPUTS_DIR, f"breach_params_{dam_id}_v1.json")
    with open(out_path, "w") as f:
        json.dump(params, f, indent=2)
    print(f"[Breach] Saved {out_path}", flush=True)
    return out_path


if __name__ == "__main__":
    # Self-test: run the Machchhu-II-style case that motivated this file
    # in the first place -- two segments, and sanity-check the outputs.
    dam_id = "khadakwasla"

    params = build_multi_segment_breach(
        volume_m3=1e8,               # placeholder reservoir volume -- swap for the real value
        height_breach_m=15.0,        # matches breach_depth already used in physics_engine.py
        dam_crest_elevation_m=100.0, # placeholder -- swap for the dam's real crest elevation
        dam_type="overtopping",
        n_segments=2,
        segment_split=[0.55, 0.45],  # slightly asymmetric, Machchhu-II style
    )

    print(json.dumps(params, indent=2))

    total_width = sum(s["width_m"] for s in params["segments"])
    assert np.isclose(total_width, params["B_avg_total_m"], rtol=1e-6), "segment widths don't sum to B_avg!"
    assert not any(np.isnan(s["width_m"]) or s["width_m"] <= 0 for s in params["segments"]), "bad segment width!"
    assert params["t_f_s"] > 0 and not np.isnan(params["t_f_s"]), "bad formation time!"

    write_breach_params(dam_id, params)
    print(f"B_avg={params['B_avg_total_m']:.1f} m across {params['n_segments']} segment(s), "
          f"t_f={params['t_f_s']:.1f} s")
    print("Self-test passed.")