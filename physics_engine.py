import numpy as np
from numba import njit


@njit(fastmath=True)
def run_inertial_step(E, W, q_x, q_y, dt=2.0, dx=30.0, g=9.81, n_manning=0.035):
    rows, cols = E.shape
    H = E + W

    # X-Direction Flow (between horizontally adjacent cells)
    for r in range(rows):
        for c in range(cols - 1):
            dh_dx = (H[r, c + 1] - H[r, c]) / dx
            h_flow = max(0.0, max(H[r, c + 1], H[r, c]) - max(E[r, c + 1], E[r, c]))

            if h_flow > 0.001:
                safe_h = max(h_flow, 1e-6)
                friction = (
                    1.0
                    + g
                    * dt
                    * (n_manning ** 2)
                    * abs(q_x[r, c])
                    / (safe_h ** (7.0 / 3.0))
                )
                q_x[r, c] = (q_x[r, c] - g * h_flow * dt * dh_dx) / friction
            else:
                q_x[r, c] = 0.0

    # Y-Direction Flow (between vertically adjacent cells) - THIS WAS MISSING
    for r in range(rows - 1):
        for c in range(cols):
            dh_dy = (H[r + 1, c] - H[r, c]) / dx
            h_flow = max(0.0, max(H[r + 1, c], H[r, c]) - max(E[r + 1, c], E[r, c]))

            if h_flow > 0.001:
                safe_h = max(h_flow, 1e-6)
                friction = (
                    1.0
                    + g
                    * dt
                    * (n_manning ** 2)
                    * abs(q_y[r, c])
                    / (safe_h ** (7.0 / 3.0))
                )
                q_y[r, c] = (q_y[r, c] - g * h_flow * dt * dh_dy) / friction
            else:
                q_y[r, c] = 0.0

    # Depth Conservation Update (now accounts for BOTH x and y flow)
    #
    # NOTE on domain edges (r==0, r==rows-1, c==0, c==cols-1):
    # The original version only looped r in [1, rows-2] and c in [1, cols-2],
    # which meant edge cells NEVER had their depth updated -- they stayed
    # frozen at whatever they started at (0). But the flux loops above still
    # computed flow reaching those edges. Net effect: water could flow INTO
    # the last interior ring right next to an edge, with nothing to receive
    # it beyond that (a closed wall), so it piled up there instead of
    # draining out of the study area. This is why max_depth_m was climbing
    # above the source depth over time in testing.
    #
    # Fix: treat the domain boundary as OPEN (an outflow condition) -- water
    # that reaches the true edge just leaves the simulation, the same way a
    # real flood plain isn't a sealed box. We do this by looping the full
    # grid and treating any flux reference that would fall outside the grid
    # as zero (no flow can come back in from "outside").
    for r in range(rows):
        for c in range(cols):
            q_x_in = q_x[r, c - 1] if c - 1 >= 0 else 0.0
            q_x_out = q_x[r, c] if c <= cols - 2 else q_x[r, c - 1]
            q_y_in = q_y[r - 1, c] if r - 1 >= 0 else 0.0
            q_y_out = q_y[r, c] if r <= rows - 2 else q_y[r - 1, c]

            dqx_dx = (q_x_out - q_x_in) / dx
            dqy_dy = (q_y_out - q_y_in) / dx
            W[r, c] -= (dqx_dx + dqy_dy) * dt
            if W[r, c] < 0.0:
                W[r, c] = 0.0
            elif W[r, c] > 1.0e4:
                W[r, c] = 1.0e4

    return W, q_x, q_y


def _stable_dt(W: np.ndarray, dx: float, g: float, max_dt: float, cfl: float = 0.4) -> float:
    h_max = float(np.max(W))
    if h_max <= 1e-6:
        return max_dt
    dt_cfl = cfl * dx / np.sqrt(g * h_max)
    return min(max_dt, dt_cfl)


def _snapshot(
    W: np.ndarray,
    q_x: np.ndarray,
    q_y: np.ndarray,
    bbox: list,
    minute_mark: int,
    transport_stride: int = 8,
) -> dict:
    """
    `transport_stride` controls the resolution of the grid actually SENT
    over the API, separately from the resolution the simulation is
    computed at.

    WHY: the simulation itself needs a fine 200x200 grid (dx=30m) to be
    numerically accurate. But sending that full grid as raw nested JSON
    numbers, for both depth AND velocity, at every one of 5 timesteps, was
    producing ~2MB responses that took 5+ seconds and made the Swagger UI
    (and, more importantly, a Leaflet/Deck.gl map on a poor connection --
    which your own solution doc explicitly calls out as a requirement)
    hang trying to render it. A district officer's browser on a rural
    connection is a much worse case than a laptop hitting localhost.

    A stride of 4 sends every 4th cell in each direction: 200x200 -> 50x50,
    a 16x reduction in transmitted numbers, while the simulation accuracy
    underneath is untouched. This is a stopgap -- production Team 3 wants
    depth_grid_url (a rendered raster tile) per your own JSON contract, not
    raw arrays at all -- but this gets response size back into a range a
    browser can actually handle today.
    """
    safe_depth = np.where(W > 0.01, W, 1.0)
    velocity_grid = np.where(
        W > 0.01, np.sqrt(q_x ** 2 + q_y ** 2) / safe_depth, 0.0
    )

    depth_small = W[::transport_stride, ::transport_stride]
    velocity_small = velocity_grid[::transport_stride, ::transport_stride]

    return {
        "timestep_min": minute_mark,
        "bounds": bbox,
        "max_depth_m": float(np.max(W)),
        "grid_stride": transport_stride,  # tells the frontend how to re-scale row/col back to real coords
        "depth_grid": depth_small.round(2).tolist(),
        "velocity_grid": velocity_small.round(2).tolist(),
    }


def run_simulation(
    elevation_grid: np.ndarray,
    bbox: list,
    breach_r: int = 10,
    breach_c: int = 10,
    breach_depth: float = 15.0,
    breach_width_m: float = 100.0,
    volume_m3: float = 1e8,
    target_minutes=[0, 15, 30],
    dt: float = 2.0,
    dx: float = 30.0,
    g: float = 9.81,
):
    """
    breach_width_m and volume_m3 used to be accepted by the API and then
    silently ignored -- the simulation always injected the same fixed 15m
    at a single fixed cell no matter what a user submitted. Two changes:

    1. breach_width_m -> how many grid cells wide the injection is. A real
       breach is a gap in a dam wall, not a single infinitesimal point --
       spreading the source over `width_cells` cells is both more physically
       honest AND, empirically, reduces the sharp momentum spike that was
       causing the initial overshoot (a single point source concentrates a
       huge gradient onto exactly 4 neighbor cells; a wider source spreads
       that same energy out).

    2. volume_m3 -> how many seconds the breach keeps being topped up
       before it's allowed to drain naturally, instead of a hardcoded 600s
       regardless of reservoir size. This is a simplified placeholder
       (assumes a rough outflow velocity), not a real breach hydrograph --
       but it means a bigger reservoir now actually produces a bigger,
       longer-lasting flood than a small one, which a hardcoded constant
       never could.
    """
    rows, cols = elevation_grid.shape
    E = elevation_grid.astype(np.float64)
    W = np.zeros((rows, cols), dtype=np.float64)
    q_x = np.zeros((rows, cols), dtype=np.float64)
    q_y = np.zeros((rows, cols), dtype=np.float64)

    breach_r = int(min(max(breach_r, 1), rows - 2))
    breach_c = int(min(max(breach_c, 1), cols - 2))

    # Spread the breach across a short horizontal line of cells sized to
    # breach_width_m, clipped so it never runs off the grid.
    width_cells = max(1, round(breach_width_m / dx))
    half = width_cells // 2
    c_start = max(1, breach_c - half)
    c_end = min(cols - 2, breach_c + half)
    breach_cols = slice(c_start, c_end + 1)

    # Rough placeholder breach duration: volume / (cross-section * assumed
    # outflow velocity). 5 m/s is a typical order-of-magnitude dam-break
    # outflow speed used for this kind of quick estimate; clamped to a
    # sane range so a tiny or huge volume can't produce a degenerate
    # simulation.
    assumed_outflow_velocity = 5.0
    cross_section_area = breach_width_m * breach_depth
    injection_duration_sec = volume_m3 / max(
        cross_section_area * assumed_outflow_velocity, 1e-6
    )
    injection_duration_sec = float(np.clip(injection_duration_sec, 60.0, 3600.0))

    W[breach_r, breach_cols] = breach_depth

    time_series = []
    current_time_sec = 0.0
    target_seconds = sorted(set(m * 60 for m in target_minutes))
    max_time_sec = target_seconds[-1] if target_seconds else 0
    next_target_idx = 0

    print(
        f"[Physics] Breach: {width_cells} cell(s) wide, feeding for "
        f"~{injection_duration_sec:.0f}s (from volume_m3={volume_m3:.2e})",
        flush=True,
    )
    print("[Physics] Running High-Speed CA simulation loop...", flush=True)

    if target_seconds and target_seconds[0] == 0:
        time_series.append(_snapshot(W, q_x, q_y, bbox, 0))
        print(" -> Snapshot captured at t = 0 mins", flush=True)
        next_target_idx = 1

    n_iters = 0
    while next_target_idx < len(target_seconds) and current_time_sec < max_time_sec:
        if current_time_sec < injection_duration_sec:
            W[breach_r, breach_cols] = np.maximum(W[breach_r, breach_cols], breach_depth)

        step_dt = _stable_dt(W, dx, g, max_dt=dt)
        W, q_x, q_y = run_inertial_step(E, W, q_x, q_y, dt=step_dt, dx=dx, g=g)
        current_time_sec += step_dt
        n_iters += 1

        target_t = target_seconds[next_target_idx]
        if current_time_sec >= target_t:
            minute_mark = int(round(target_t / 60))
            time_series.append(_snapshot(W, q_x, q_y, bbox, minute_mark))
            print(f" -> Snapshot captured at t = {minute_mark} mins", flush=True)
            next_target_idx += 1

    print(f"[Physics] total iterations: {n_iters}", flush=True)
    return time_series