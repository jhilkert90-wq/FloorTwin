# Plan: tune controller C automatically (like the nightly fit)

Status: **built in 0.124.0, under trial** (`cascade_autotune`, `ctune.py`, `hpsim.py`; see `docs/ARCHITECTURE.md`). Differences to the
proposal below: 28 days, weekly, a gain grid of 1 to 4, held-out days instead of fixed thresholds. The text below is the
proposal of 2026-12-02, unchanged.

## Can it work like the fit? – Yes, with limits
The nightly fit already has everything a tuner needs: a validated two-node model and 60 days of
10-minute data (outdoor, PV, fireplace, heat, room). A tuner would replay the last ~14 days on
the freshly fitted model, run controller C in closed loop with candidate settings and keep the
best one.

| Parameter | Today | Candidates |
|---|---|---|
| `cascade_kp` | 2.0 | 1.0, 1.5, 2.0, 3.0 |
| `cascade_ti_hours` | 12 | 0 (off), 6, 12, 24 |
| `cascade_slab_hours` | 2.5 | 1.5, 2.5, 4.0 |

48 combinations × 14 days × 144 steps run in a few seconds with numpy.

**Objective:** room RMS error to the target + penalty for time below target − 0.2 K + small
penalty for outlet movement (K per hour) + penalty for on/off changes of the simulated heat
(below `hp_min_heat_kw`).

**Acceptance (like the fit):** a new set only if it is ≥ 5 % better on held-out days, at most one
grid step per night, and the same direction on two nights in a row.

## Limits
- **Model-based:** the closed loop runs on the model. If the model is a bit optimistic, the tuner
  prefers aggressive gains. The held-out days and the plan-vs-reality page (0.23.0) are the check.
- **Heat pump behaviour:** the NIBE's degree-minute start delay and minimum stage are not in the
  model. Without them the tuner would underrate calm settings. Before tuning, a simple NIBE
  emulator (GM integration, start at gm_start, stop at 0, minimum stage) would have to be added
  to the replay – this is the main effort.
- **Benefit with the storage plan active:** C then only gives the baseline and the fallback; the
  room is already within ±0.04 K. The gain is small; it matters for `storage_mode: off/shadow`.

## Proposed steps
1. NIBE emulator for the replay (GM, start/stop, minimum stage) – also useful for the storage
   replay (phase 3), which today assumes the planned heat arrives.
2. Tuner in the nightly fit process, `cascade_autotune: off | shadow | on` (default shadow):
   shadow only shows the suggestion on the page "Nächtlicher Fit".
3. After some weeks of shadow suggestions: `on` writes accepted sets like the fit.
