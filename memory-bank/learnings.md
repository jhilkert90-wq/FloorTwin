# Learnings

## Data and physics
- Validation 2026-11-10 to 30, prediction MAE after 1/4/8 h:
  - P3b: 0.039 / 0.097 / 0.139 K;
  - legacy: 0.17 / 0.44 / 0.55 K.
- 60-day fit: validation MAE after 4 h ≈ 0.09–0.10 K.
- Fit with the 55 °C fireplace threshold: cr 28.6, cs 6.03, r 0.777, u 0.131, gpv 1.01, bl 0.378,
  gfp 5.05, q0 −0.156, s0 1.24, η 1 (time constants 2.5 h / 46 h).
- The HA event grid and the CSV grid agree within 0.1 % in energy.
- An air-source heat pump without sun needs about 12 % more heat than the building heat curve
  suggests; the legacy building curve was too flat.
- The disturbance σ must be slow (0.001 kW): faster values worsened the 4-h prediction.
- In shadow, an integrator winds up on errors of the real controller, so Ti = 0 in the legacy
  shadow. In FloorTwin, Ti = 12 h is active because C acts itself.
- Controller C feed-forward over 2 × screed time only. Averaging over the full 12 h lets
  tomorrow's midday sun lower the screed target in the night.

## Simulation (closed loop, tests/fake_ha.py house)
- A setpoint step 21.8 → 22.3 °C settles within ±0.1 K; overshoot ≤ 0.18 K.
- With a 30 % model mismatch it stays within ±0.1 K, with 7–19 outlet changes in 72 h.

## Pitfalls found
- Rounding an interval to whole minutes adds an edge minute (11 instead of 10 samples):
  integrate the zero-order hold exactly.
- In shadow, predictions must be checked against the outlet that really reached the heat pump,
  not FloorTwin's own outlet.
- The step limit after the clamp can lead back outside the bounds: clamp again at the end.
- A shell command with `key: value` inside a plain YAML scalar breaks the whole workflow file;
  GitHub then shows a failed run with no jobs. Use block scalars (`run: |`).
- Starting a subprocess with `open()` as stdout leaks the parent's file handle unless it is
  closed.
